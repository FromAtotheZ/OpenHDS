"""RAM rework: the SCPI command tree as a prebuilt table in flash (HDS2202S, firmware V2.5.1 = target a05; the
addresses and checksums of another stock image come from its table in tools/targets, see select()).

    report = apply(image, 0x0800C800, table_addr)

The stock firmware builds the tree in RAM at start-up (FUN_0801D7B8, 124 calls of add_node) and only
reads it afterwards. apply():

  1. emulates the image's own builder (scpi_emu, Unicorn) and takes the finished tree from the emulated
     RAM, so repurposed nodes of a patched image come out as that image builds them;
  2. writes a copy of that RAM block into flash at table_addr, with every pointer that points into the
     block (child-list heads, next links) moved by the same distance;
  3. points the two literal words through which the dispatcher and the child lookup reach the tree at
     the flash copy;
  4. replaces the one `bl builder` in the start-up path by two `nop`s.

Nothing else changes. The builder and add_node stay in the image as dead code (the node names are
strings inside the builder's literal pools and are still used), so the table can be regenerated and
checked against the builder at any time.

apply() raises ReworkError and leaves `image` untouched when anything is not as expected: a site it
touches, a function it relies on, an unknown reference to the tree, a builder that reads or writes
outside its own data, a malformed tree, a table address that overlaps something in use.
"""
import hashlib
import struct

import scpi_emu as E
import static_scan

TABLE_ALIGN = 4
NOP2 = bytes.fromhex("00bf00bf")                # nop; nop  (0xBF00, the encoding main itself starts with)
VECTORS = 0x130                                 # the vector table at the start of the image (the MCU's, not the firmware's)

# ---- the stock image's facts: from the target's table (tools/targets/<target>.py) --------------
# select() sets, as names of this module: MAX_NODES (the table's SCPI_MAX_NODES) and its group SCPI_REWORK:
# FUNCTIONS, ADD_NODE_FN, BUILDER_END, MAIN_END, LITERAL_LOADS, DISPATCH_CALLER, LOOKUP_CALLER (and what
# static_scan.py's report uses); scpi_emu (E) gets its addresses from the same table.


def select(name=E.targets.DEFAULT):
    """Use target `name` here and in scpi_emu (and the target's RAM in static_scan)."""
    t = E.select(name)
    static_scan.RAM_HI = E.RAM_LO + E.RAM_SIZE       # (0x20010000 on the 512 KB board, 0x20018000 on the 1 MB one)
    globals().update({n: getattr(t.SCPI_REWORK, n) for n in vars(t.SCPI_REWORK) if n.isupper()})
    globals()["MAX_NODES"] = t.SCPI_MAX_NODES
    globals()["BUILDER_HELPERS"] = getattr(t.SCPI_REWORK, "BUILDER_HELPERS", ())     # library code the builder runs (strcpy)
    return t


select(E.TARGET.NAME)


class ReworkError(ValueError):
    pass


def _need(cond, msg):
    if not cond:
        raise ReworkError(msg)


def _w(image, base, addr):
    return struct.unpack_from("<I", image, addr - base)[0]


def _branch_target(image, base, addr):
    """Target of a Thumb-2 BL / B.W at addr, or None."""
    hi, lo = struct.unpack_from("<HH", image, addr - base)
    if (hi & 0xF800) != 0xF000 or (lo & 0xD000) not in (0xD000, 0x9000):
        return None
    s, j1, j2 = (hi >> 10) & 1, (lo >> 13) & 1, (lo >> 11) & 1
    off = (s << 24) | ((1 - (j1 ^ s)) << 23) | ((1 - (j2 ^ s)) << 22) | ((hi & 0x3FF) << 12) | ((lo & 0x7FF) << 1)
    return addr + 4 + off - ((1 << 25) if s else 0)


def _ldr_literal(image, base, addr):
    """Literal address of a 16-bit `ldr rt, [pc, #imm]` at addr, or None."""
    op = struct.unpack_from("<H", image, addr - base)[0]
    if (op & 0xF800) != 0x4800:
        return None
    return ((addr + 4) & ~3) + (op & 0xFF) * 4


def find_callers(image, base, targets):
    """{target: [addresses of BL / B.W instructions]} over every even offset of the image."""
    out = {t: [] for t in targets}
    for a in range(base, base + len(image) - 3, 2):
        t = _branch_target(image, base, a)
        if t in out:
            out[t].append(a)
    return out


def find_words(image, base, lo, hi, skip=()):
    """Addresses (every even offset) of 32-bit words with lo <= value < hi."""
    out = []
    for first in (0, 2):
        n = (len(image) - first) // 4
        for i, v in enumerate(struct.unpack_from(f"<{n}I", image, first)):
            if lo <= v < hi:
                a = base + first + 4 * i
                if not any(s <= a < e for s, e in skip):
                    out.append(a)
    return sorted(out)


def emulate_builder(image, base):
    """Run the image's builder in emulation. Returns dict with the RAM block and the checked tree."""
    E.check_code(image, base, allow_stopped_builder=True)
    b = E.tree_bases(image, base)
    m = E.Machine(image, base)
    E.start_up(m, through_main=False)           # reset vector .. C library init (.data, .bss) .. main entry
    sp = m.reg(13)
    counters0 = (m.rd32(b["n_nodes_var"]), m.rd32(b["n_links_var"]))
    log = []
    h = m.watch(E.RAM_LO, E.RAM_LO + E.RAM_SIZE, log)
    m.periph_reads = m.periph_writes = 0
    at = m.call(E.BUILDER)
    m.uc.hook_del(h)
    _need(at == E.TRAP and m.reg(13) == sp, "builder did not return cleanly")
    _need(m.periph_reads == m.periph_writes == 0, "builder touched a peripheral")
    n_nodes, n_links = m.rd32(b["n_nodes_var"]), m.rd32(b["n_links_var"])
    _need(0 < n_links < MAX_NODES and 0 < n_nodes < MAX_NODES, f"node / link counters {n_nodes}, {n_links}")
    ram_lo = b["nodes"]
    nodes_end = b["nodes"] + E.NODE_SIZE * MAX_NODES
    ram_hi = b["links"] + E.LINK_SIZE * (n_links + 1)
    _need(E.RAM_LO <= ram_lo and nodes_end <= b["links"] and ram_hi <= sp - 0x400 and ram_hi - ram_lo <= 0x2000,
          f"tree layout {ram_lo:#x} / {b['links']:#x} / {ram_hi:#x} not as expected")
    counters = {b["n_nodes_var"], b["n_links_var"]}
    written = set()
    for pc, kind, addr, size, value in log:
        in_tree = ram_lo <= addr and addr + size <= ram_hi
        in_stack = sp - 0x100 <= addr and addr + size <= sp
        _need(in_tree or in_stack or (addr in counters and size in (1, 4)),
              f"builder {'writes' if kind == 'w' else 'reads'} {addr:#010x} at pc {pc:#010x}: outside its own data")
        _need(E.BUILDER <= pc < BUILDER_END or FUNCTIONS[ADD_NODE_FN][0] <= pc <
              FUNCTIONS[ADD_NODE_FN][1] or any(lo <= pc < hi for lo, hi in BUILDER_HELPERS), f"builder run left its code: pc {pc:#010x}")
        if kind == "w":
            written.update(range(addr, addr + size))
        elif in_tree or in_stack:
            _need(all(a in written for a in range(addr, addr + size)),
                  f"builder reads {addr:#010x} at pc {pc:#010x} before writing it")
    tree = E.read_tree(m.rd32, b["nodes"], m.cstr, MAX_NODES)
    _need(len(tree["links"]) == n_links and len(tree["nodes"]) == n_links + 1,
          f"{len(tree['nodes']) - 1} nodes reachable, counters say {n_links} links")
    _need(max(tree["nodes"]) == n_nodes, "highest node index differs from the node counter")
    return {"bases": b, "ram_lo": ram_lo, "ram_hi": ram_hi, "block": m.rd(ram_lo, ram_hi - ram_lo),
            "tree": tree, "n_nodes": n_nodes, "n_links": n_links, "counters_before": counters0,
            "written": written, "sp": sp}


def _check_tree(image, base, built):
    """Every pointer of the tree is what it should be. Returns the ranges the tree depends on."""
    end = base + len(image)
    b, tree = built["bases"], built["tree"]
    used = []
    for idx, n in tree["nodes"].items():
        if idx == 0:
            continue
        if E.NAME_INLINE:
            at = n["name_addr"] - built["ram_lo"]
            raw = bytes(built["block"][at:at + E.OFF_QUERY]).split(b"\0", 1)[0]
            _need(0 < len(raw) < E.OFF_QUERY and all(0x30 <= c <= 0x7A for c in raw), f"node {idx}: name {raw!r}")
        else:
            _need(base <= n["name_addr"] < end, f"node {idx}: name pointer {n['name_addr']:#x} outside the image")
            raw = bytes(image[n["name_addr"] - base:n["name_addr"] - base + 32]).split(b"\0", 1)[0]
            _need(0 < len(raw) < 32 and all(0x30 <= c <= 0x7A for c in raw), f"node {idx}: name {raw!r}")
            used.append((n["name_addr"], n["name_addr"] + len(raw) + 1))
        for kind in ("query", "setter"):
            h = n[kind]
            _need(h == 0 or (h & 1 and base + VECTORS <= h - 1 < end),
                  f"node {idx} ({n['path']}): {kind} {h:#x} is not a Thumb function in the image")
            if h:
                used.append((h - 1, h + 1))
    for link, rec in tree["links"].items():
        _need(rec["pad"] == 0, f"link {link:#x}: padding bytes not zero")
        _need((link - b["links"]) % E.LINK_SIZE == 0 and b["links"] < link < built["ram_hi"],
              f"link {link:#x} is not a record of the link array")
    return used


def build_table(built, table_addr):
    """The RAM block as it has to look in flash at table_addr. Returns (bytes, relocation list)."""
    b = built["bases"]
    lo, hi = built["ram_lo"], built["ram_hi"]
    delta = table_addr - lo
    out = bytearray(built["block"])
    pointer_slots = {b["nodes"] + E.NODE_SIZE * i + E.OFF_CHILD for i in range(MAX_NODES)}
    pointer_slots |= {b["links"] + E.LINK_SIZE * i + 4 for i in range(1, built["n_links"] + 1)}
    relocs = []
    for a in range(lo, hi, 4):
        v = struct.unpack_from("<I", out, a - lo)[0]
        if a in pointer_slots:
            if v == 0:
                continue
            _need(b["links"] < v < hi and (v - b["links"]) % E.LINK_SIZE == 0,
                  f"{a:#x}: tree pointer {v:#x} does not point at a link record")
            struct.pack_into("<I", out, a - lo, v + delta)
            relocs.append((a + delta, v, v + delta))
        else:
            _need(not E.RAM_LO <= v < E.RAM_LO + E.RAM_SIZE, f"{a:#x}: unexpected RAM pointer {v:#x} in the tree")
    return bytes(out), relocs


def _summary(data):
    n = len(data)
    ff, zero = data.count(0xFF), data.count(0)
    if ff == n:
        return "all 0xFF (erased)"
    if zero == n:
        return "all 0x00"
    return f"{n - ff - zero} of {n} bytes neither 0x00 nor 0xFF (sha256 {hashlib.sha256(data).hexdigest()[:16]})"


def apply(image: bytearray, base: int, table_addr: int, *, ignore_refs=()) -> dict:
    """Move the SCPI tree of `image` into flash at `table_addr`. See the module text.

    ignore_refs: flash ranges (lo, hi) that are not searched for references to the tree's RAM, for code
    of your own that already uses the freed RAM. Returns the report; raises ReworkError otherwise.
    `image` is changed only if everything succeeded.
    """
    try:
        return _apply(image, base, table_addr, ignore_refs)
    except ReworkError:
        raise
    except Exception as e:                       # an emulation fault, a malformed structure: refuse as well
        raise ReworkError(f"{type(e).__name__}: {e}") from e


def _apply(image, base, table_addr, ignore_refs):
    _need(isinstance(image, bytearray), "image must be a bytearray")
    _need(base == E.BASE, f"base {base:#x}: this firmware is linked for {E.BASE:#x}")
    end = base + len(image)
    _need(E.MAIN + 0x100 < end <= E.SLOT_END, f"image of {len(image)} bytes does not fit the application slot")
    # --- the image looks as expected -------------------------------------------------------
    try:
        E.check_code(image, base)
    except ValueError as e:
        raise ReworkError(str(e)) from None
    for name, (lo, hi, digest) in FUNCTIONS.items():
        got = hashlib.sha256(image[lo - base:hi - base]).hexdigest()[:16]
        _need(got == digest, f"{name}: code differs from stock {E.TARGET.VERSION} ({got})")
    for insn, lit in LITERAL_LOADS:
        _need(_ldr_literal(image, base, insn) == lit, f"{insn:#x}: not the expected ldr of the tree base")
    b = E.tree_bases(image, base)
    for lit in (E.LIT_DISPATCH, E.LIT_LOOKUP, E.LIT_BUILDER):
        _need(_w(image, base, lit) == b["nodes"], f"literal {lit:#x} is {_w(image, base, lit):#x}, "
              f"add_node uses {b['nodes']:#x}")
    callers = find_callers(image, base, [E.BUILDER, E.WRAPPER, E.ADD_NODE, E.DISPATCH, E.LOOKUP])
    _need(callers[E.BUILDER] == [E.WRAPPER_BL], f"builder callers: {[hex(a) for a in callers[E.BUILDER]]}")
    _need(callers[E.WRAPPER] == [E.MAIN_CALLS_WRAPPER], f"wrapper callers: {[hex(a) for a in callers[E.WRAPPER]]}")
    _need(callers[E.ADD_NODE] and all(E.BUILDER <= a < BUILDER_END for a in callers[E.ADD_NODE]),
          "add_node is called from outside the builder")
    _need(callers[E.DISPATCH] == [DISPATCH_CALLER] and callers[E.LOOKUP] == [LOOKUP_CALLER], "dispatcher / lookup callers")
    for f in (E.BUILDER, E.WRAPPER, E.ADD_NODE, E.DISPATCH, E.LOOKUP):
        ptrs = find_words(image, base, f | 1, (f | 1) + 1)
        _need(not ptrs, f"function pointer to {f:#x} at {[hex(a) for a in ptrs]}")
    # --- the tree, from the image's own builder ----------------------------------------------
    built = emulate_builder(image, base)
    in_use = _check_tree(image, base, built)
    ram_lo, ram_hi = built["ram_lo"], built["ram_hi"]
    size = ram_hi - ram_lo
    # --- who else can reach that RAM (static_scan: literals, base + offset, what stays unresolved) ----
    alloc_hi = built["bases"]["links"] + E.LINK_SIZE * MAX_NODES      # the link array has 126 slots too
    known = {E.LIT_DISPATCH, E.LIT_LOOKUP, E.LIT_BUILDER, E.LIT_ADD_NODES, E.LIT_ADD_LINKS}
    tree_code = [(E.BUILDER, BUILDER_END), (E.ADD_NODE, E.LIT_ADD_LINKS + 4), (E.DISPATCH, E.LIT_DISPATCH + 4),
                 (E.LOOKUP, E.LIT_LOOKUP + 4)]
    inside = lambda pc: any(lo <= pc < hi for lo, hi in tree_code)
    st = static_scan.scan(image, base, ram_lo, alloc_hi, skip=ignore_refs)
    pointing = {a for a, (v, _) in st["literals"].items() if ram_lo <= v < alloc_hi}
    _need(known <= pointing, f"tree literals not found: {sorted(hex(a) for a in known - pointing)}")
    for a in known:
        _need(all(inside(i) for i in st["literals"][a][1]), f"literal {a:#x} is loaded from outside the tree code")
    bad = [f"{pc:#010x} {'writes' if k == 'w' else 'reads'} {addr:#010x}" for pc, k, addr, size, lit, ld in st["hits"]
           if not inside(pc)]
    bad += [f"{pc:#010x}: pointer {value:#010x} {why}" for pc, why, value, lit, ld in st["unresolved"]
            if ram_lo <= value < alloc_hi and not inside(pc)]
    _need(not bad, "code outside the tree functions reaches the tree's RAM: " + "; ".join(bad[:6]))
    _need(st["above"][0] >= alloc_hi, f"access at {st['above'][0]:#x} inside the link array")
    anchors = sorted(pointing - known)       # literals with a value inside the block, used only as a base for
    lookalikes = st["lookalikes"]            # accesses outside it (a compiler's section anchor)
    # --- the table address ---------------------------------------------------------------------
    _need(table_addr % TABLE_ALIGN == 0, f"table address {table_addr:#x} is not 4-byte aligned")
    _need(base + VECTORS <= table_addr and table_addr + size <= end,
          f"table {table_addr:#x}..{table_addr + size:#x} is not inside the image {base:#x}..{end:#x}")
    in_use += [(lo, hi) for lo, hi, _ in FUNCTIONS.values()]
    in_use += [(E.BUILDER, BUILDER_END), (FUNCTIONS[ADD_NODE_FN][0], E.LIT_ADD_LINKS + 4),
               (E.MAIN, MAIN_END), (E.LIT_DISPATCH, E.LIT_DISPATCH + 4), (E.LIT_LOOKUP, E.LIT_LOOKUP + 4)]
    for lo, hi in in_use:
        _need(table_addr + size <= lo or hi <= table_addr,
              f"table {table_addr:#x}..{table_addr + size:#x} overlaps {lo:#x}..{hi:#x}, which the tree needs")
    table, relocs = build_table(built, table_addr)
    # --- patch a copy ------------------------------------------------------------------------------
    new = bytearray(image)
    changes = []

    def put(addr, data, what, context=None):
        old = bytes(new[addr - base:addr - base + len(data)])
        new[addr - base:addr - base + len(data)] = data
        changes.append({"addr": addr, "end": addr + len(data), "what": what, "before": old.hex(),
                        "after": bytes(data).hex(), "context": context})

    put(table_addr, table, "tree table (data)")
    put(E.LIT_DISPATCH, struct.pack("<I", table_addr), f"literal: tree base, dispatcher FUN_{E.DISPATCH:08X}",
        [i for i, lit in LITERAL_LOADS if lit == E.LIT_DISPATCH])
    put(E.LIT_LOOKUP, struct.pack("<I", table_addr), f"literal: tree base, child lookup FUN_{E.LOOKUP:08X}",
        [i for i, lit in LITERAL_LOADS if lit == E.LIT_LOOKUP])
    put(E.WRAPPER_BL, NOP2, f"start-up wrapper FUN_{E.WRAPPER:08X}: bl builder -> nop; nop", [E.WRAPPER])
    # --- check the result before the caller's image is touched ------------------------------------
    diff = [base + i for i in range(len(new)) if new[i] != image[i]]
    _need(all(any(c["addr"] <= a < c["end"] for c in changes) for a in diff), "bytes changed outside the plan")
    delta = table_addr - ram_lo
    flash_tree = E.read_tree(lambda a: _w(new, base, a), table_addr,
                             lambda a: bytes(new[a - base:a - base + 32]).split(b"\0", 1)[0].decode("latin-1"),
                             MAX_NODES)
    ram_tree = built["tree"]
    _need(set(flash_tree["nodes"]) == set(ram_tree["nodes"]), "flash tree: node set differs")
    for idx, n in ram_tree["nodes"].items():
        f = flash_tree["nodes"][idx]
        moved = delta if E.NAME_INLINE and idx else 0    # (the name lies in the record, so it moves with it)
        _need((f["name_addr"] - moved, f["query"], f["setter"], f["parent"], f["children"]) ==
              (n["name_addr"], n["query"], n["setter"], n["parent"], n["children"]) and
              f["child_head"] == (n["child_head"] + delta if n["child_head"] else 0),
              f"flash tree: node {idx} differs")
    again = emulate_builder(new, base)           # the builder, now dead code, still builds the same block
    _need(again["block"] == built["block"] and again["ram_lo"] == ram_lo, "builder of the new image differs")
    # --- report -----------------------------------------------------------------------------------
    for c in changes:
        a, n = c["addr"], c["end"] - c["addr"]
        if c["context"] is None:                 # the table: data, no disassembly
            c["before_dis"] = [f"{a:08x}..{a + n:08x}: {_summary(bytes.fromhex(c['before']))}"]
            c["after_dis"] = [f"{a:08x}..{a + n:08x}: {n} bytes of tree data ({len(relocs)} pointers moved by "
                              f"{delta:+#x})"]
        elif a == E.WRAPPER_BL:
            c["before_dis"] = E.disasm(image, E.WRAPPER, 8, base)
            c["after_dis"] = E.disasm(new, E.WRAPPER, 8, base)
        else:
            loads = sum((E.disasm(image, i, 2, base) for i in c["context"]), [])
            c["before_dis"] = loads + [f"{a:08x}:  {c['before']}  .word {_w(image, base, a):#010x}"]
            c["after_dis"] = loads + [f"{a:08x}:  {c['after']}  .word {_w(new, base, a):#010x}"]
        del c["context"]
    loads = static_scan.literal_loads(image, base)   # literals that some ldr reads and that point into the table area
    words_into = [a for a in find_words(image, base, table_addr, table_addr + size) if a in loads]
    report = {
        "tree": {"nodes": built["n_links"], "links": built["n_links"], "highest_index": built["n_nodes"],
                 "ram_node_array": (built["bases"]["nodes"], built["bases"]["nodes"] + E.NODE_SIZE * MAX_NODES),
                 "ram_link_array": (built["bases"]["links"], ram_hi)},
        "table": {"addr": table_addr, "end": table_addr + size, "size": size, "pointers_moved": len(relocs),
                  "delta": delta, "overwritten": _summary(bytes(image[table_addr - base:table_addr - base + size]))},
        "changes": changes,
        "changed_bytes": len(diff),              # bytes whose value differs (a table byte can equal the old one)
        "bytes_in_changed_ranges": sum(c["end"] - c["addr"] for c in changes),
        "changed_stock_instructions": [{"addr": E.WRAPPER_BL, "before": f"bl {E.BUILDER:#x}", "after": "nop; nop"}],
        "changed_literal_words": [E.LIT_DISPATCH, E.LIT_LOOKUP],
        "freed_ram": [{"lo": ram_lo, "hi": ram_hi, "size": size,
                       "note": ".bss: zeroed by the C library at every start, then untouched"}],
        "also_unused": [{"lo": ram_hi, "hi": alloc_hi, "size": alloc_hi - ram_hi,
                         "note": "spare slot(s) at the end of the link array: never written or read, the next "
                                 f"object that code addresses starts at {st['above'][0]:#010x} (inferred size)"},
                        {"lo": built["bases"]["n_nodes_var"], "hi": built["bases"]["n_links_var"] + 4, "size": 8,
                         "note": f"the builder's two counters, in .data: start-up writes "
                                 f"{built['counters_before'][0]} and {built['counters_before'][1]} there"}],
        "dead_code_left": [{"lo": E.BUILDER, "hi": BUILDER_END,
                            "note": "builder; its literal pools hold the node names, which are still in use"},
                           {"lo": E.ADD_NODE, "hi": E.LIT_ADD_LINKS + 4, "note": "add_node"},
                           {"lo": E.LIT_BUILDER, "hi": E.LIT_BUILDER + 4,
                            "note": "literals of the dead code still name the old RAM addresses"}],
        "static_scan": {"walks": st["walks"], "resolved_accesses": st["accesses"], "hits_outside_tree_code": 0,
                        "base_literals_inside_block": [(a, st["literals"][a][0]) for a in anchors],
                        "nearest_access_below": st["below"][0], "nearest_access_above": st["above"][0]},
        "lookalike_words": lookalikes,
        "warnings": ([f"{len(words_into)} literal(s) of the image point into the table area, e.g. "
                      f"{', '.join(hex(a) for a in words_into[:8])}: something may still use what was there"]
                     if words_into else []),
    }
    image[:] = new
    return report


def format_report(r):
    out = [f"tree: {r['tree']['nodes']} nodes (highest index {r['tree']['highest_index']}), "
           f"{r['tree']['links']} link records",
           f"table: {r['table']['size']} bytes at {r['table']['addr']:#010x}..{r['table']['end']:#010x}, "
           f"{r['table']['pointers_moved']} pointers moved by {r['table']['delta']:+#x}; "
           f"overwrote: {r['table']['overwritten']}",
           f"bytes written: {r['bytes_in_changed_ranges']} in {len(r['changes'])} ranges "
           f"({r['changed_bytes']} of them differ from what was there)"]
    for c in r["changes"]:
        out.append(f"\n{c['addr']:#010x}..{c['end']:#010x}  {c['what']}")
        out += ["  before  " + line for line in c["before_dis"]]
        out += ["  after   " + line for line in c["after_dis"]]
    out.append("")
    for f in r["freed_ram"]:
        out.append(f"RAM now unused: {f['lo']:#010x}..{f['hi']:#010x} ({f['size']} bytes; {f['note']})")
    for f in r["also_unused"]:
        out.append(f"also unused:    {f['lo']:#010x}..{f['hi']:#010x} ({f['size']} bytes; {f['note']})")
    for f in r["dead_code_left"]:
        out.append(f"dead, kept:     {f['lo']:#010x}..{f['hi']:#010x} ({f['note']})")
    ss = r["static_scan"]
    out.append(f"static scan: {ss['walks']} walks from loads of RAM addresses, {ss['resolved_accesses']} resolved "
               f"accesses, none inside the block from outside the tree code; nearest below ends at "
               f"{ss['nearest_access_below']:#010x}, nearest above starts at {ss['nearest_access_above']:#010x}")
    for a, v in ss["base_literals_inside_block"]:
        out.append(f"  literal {a:#010x} = {v:#010x} lies inside the block but is only a base for accesses outside it")
    out.append(f"{len(r['lookalike_words'])} words of the image have a value inside the old RAM block but are "
               "read by no pc-relative load (instruction halves, bitmaps): not references")
    out += ["WARNING: " + w for w in r["warnings"]]
    return "\n".join(out)


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 4:
        sys.exit("usage: ram_scpi.py <image .bin | package .upp> <table address, hex> <output .bin>\n"
                 "writes the reworked application image; never touches the input")
    img = E.load_image(sys.argv[1])
    rep = apply(img, E.BASE, int(sys.argv[2], 16))
    open(sys.argv[3], "wb").write(img)
    print(format_report(rep))
