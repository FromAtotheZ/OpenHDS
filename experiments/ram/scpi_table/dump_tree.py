"""Dump the SCPI command tree an application image builds at start-up (emulation only).

    python dump_tree.py [stock | patched | path to .bin / .upp] ...      -> results/tree_<name>.txt

The tree is taken twice and the two results must be identical:
  start_up  the image runs from its reset vector: SystemInit, C library init (.data unpacked, .bss cleared),
            main, main's first three init calls (stub hardware), and then main's own call of the builder;
  direct    reset vector .. C library init, then the builder function is called on its own.
The direct call is sound because the builder reads nothing but its own data: the two counters (initialised
by .data), the child-list heads it has just cleared, and the links it has just written. dump_tree checks
exactly that with a read / write hook over the whole RAM during the builder run.
"""
import os
import sys

sys.dont_write_bytecode = True
import ram_scpi as R
import scpi_emu as E

HERE = os.path.dirname(os.path.abspath(__file__))


def dump(name, path):
    image = E.load_image(path)
    out = [f"SCPI tree of {os.path.relpath(path, E.ROOT)} ({name})", ""]
    built = R.emulate_builder(image, E.BASE)                    # direct call, with the read / write checks
    m, b, tree, info = E.build_tree(image, via="start_up")      # the device's own path
    lo, hi = built["ram_lo"], built["ram_hi"]
    same = m.rd(lo, hi - lo) == built["block"] and (info["n_nodes"], info["n_links"]) == (built["n_nodes"], built["n_links"])
    out.append(f"start-up path and direct builder call give the same {hi - lo} bytes: {'yes' if same else 'NO'}")
    if not same:
        raise SystemExit("\n".join(out))
    nodes, links = tree["nodes"], tree["links"]
    nb, lb = b["nodes"], b["links"]
    out += [
        f"counters: nodes {b['n_nodes_var']:#010x}: {built['counters_before'][0]} -> {built['n_nodes']}, "
        f"links {b['n_links_var']:#010x}: {built['counters_before'][1]} -> {built['n_links']}",
        f"node array  {nb:#010x}..{nb + 16 * R.MAX_NODES:#010x}  126 records of 16 bytes "
        f"(name, query, setter, first child link); the builder clears the 126 child-link words",
        f"            record 0 is the root (only its child-link word {nb + 12:#010x} is used), record 1 is never "
        f"used, records 2..{built['n_nodes']} are the {len(nodes) - 1} nodes",
        f"link array  {lb:#010x}..{lb + 8 * R.MAX_NODES:#010x}  records of 8 bytes (u8 node index, 3 unused "
        f"bytes, next link); records 1..{built['n_links']} used = {lb + 8:#010x}..{hi:#010x}",
        f"bytes the builder writes: {len([a for a in built['written'] if lo <= a < hi])} of {hi - lo} in "
        f"{lo:#010x}..{hi:#010x}; lowest {min(a for a in built['written'] if a >= lo and a < hi):#010x}, "
        f"highest {max(a for a in built['written'] if a < hi):#010x}",
        "the builder reads only: its own stack frame, the two counters, and tree bytes it wrote before "
        "(checked by hook; anything else would have raised)",
        "",
    ]
    heads = [(n["addr"] + 12, n["child_head"]) for n in nodes.values() if n["child_head"]]
    nexts = [(a + 4, l["next"]) for a, l in links.items() if l["next"]]
    names = {n["name_addr"] for i, n in nodes.items() if i}
    handlers = {n[k] for i, n in nodes.items() if i for k in ("query", "setter") if n[k]}
    out += [
        "pointers inside the block:",
        f"  {len(heads) + len(nexts)} point into the block itself (RAM -> RAM; these move with the block): "
        f"{len(heads)} first-child links (one per parent, root included), {len(nexts)} next links; all point "
        f"at link records {min(v for _, v in heads + nexts):#010x}..{max(v for _, v in heads + nexts):#010x}",
        f"  {len(nodes) - 1} name pointers -> {len(names)} strings in flash {min(names):#010x}..{max(names):#010x} "
        f"(the builder's literal pools)",
        f"  {sum(1 for i, n in nodes.items() if i and n['query'])} query and "
        f"{sum(1 for i, n in nodes.items() if i and n['setter'])} setter pointers -> {len(handlers)} functions in "
        f"flash {min(handlers) & ~1:#010x}..{max(handlers) & ~1:#010x} (bit 0 set: Thumb)",
        "",
        f"{'idx':>3} {'record':>10} {'link':>10} {'next':>10} {'children':>10}  {'setter':>10} {'query':>10}  "
        f"{'name@':>10}  path",
    ]

    def walk(idx, depth):
        n = nodes[idx]
        if idx:
            link = n["link"]
            out.append(f"{idx:3} {n['addr']:#010x} {link:#010x} {links[link]['next'] or 0:#010x} "
                       f"{n['child_head']:#010x}  {n['setter']:#010x} {n['query']:#010x}  {n['name_addr']:#010x}  "
                       f"{'  ' * (depth - 1)}{n['path']}")
        for c in n["children"]:
            walk(c, depth + 1)
    walk(0, 0)
    out += ["", "RAM -> RAM pointers (address: value):"]
    for a, v in sorted(heads + nexts):
        out.append(f"  {a:#010x}: {v:#010x}  ({'first child of node ' + str((a - 12 - nb) // 16) if a < lb else 'next link'})")
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    dest = os.path.join(HERE, "results", f"tree_{name}.txt")
    with open(dest, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    depth = lambda i: 0 if not i else 1 + depth(nodes[i]["parent"])
    print(f"{name}: {len(nodes) - 1} nodes, {len(links)} links, {len(nodes[0]['children'])} at the root, deepest "
          f"level {max(depth(i) for i in nodes)}, branch nodes {sum(1 for i, n in nodes.items() if i and n['children'])}, "
          f"block {lo:#010x}..{hi:#010x} -> {os.path.relpath(dest, HERE)}")
    return tree


if __name__ == "__main__":
    for arg in sys.argv[1:] or ["stock", "patched"]:
        path = {"stock": E.STOCK_BIN, "patched": E.PATCHED_UPP}.get(arg, arg)
        dump(arg if arg in ("stock", "patched") else os.path.splitext(os.path.basename(arg))[0], path)
