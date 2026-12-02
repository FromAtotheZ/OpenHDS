#!/usr/bin/env python3
"""Flatten a CMSIS-SVD file into a TSV the Ghidra setup script can read.

Output lines (tab separated):
    PERIPH  <base>  <size>  <name>
    REG     <addr>  <bits>  <PERIPH_REG>
    IRQ     <num>   0       <name>

Usage: python svd2labels.py GD32F30x_XD.svd out.tsv
"""
import sys
import xml.etree.ElementTree as ET


def num(s):
    return int(s.strip(), 0)


def main(svd_path, out_path):
    # GigaDevice's SVDs have whitespace before the XML declaration
    root = ET.fromstring(open(svd_path, "rb").read().lstrip())
    default_bits = num(root.findtext("size", "32"))
    periphs = {p.findtext("name"): p for p in root.iter("peripheral")}
    lines, irqs = [], {}

    for name, p in periphs.items():
        base = num(p.findtext("baseAddress"))
        src = periphs.get(p.get("derivedFrom"), p)
        block = p.find("addressBlock")
        if block is None:
            block = src.find("addressBlock")
        size = num(block.findtext("size")) if block is not None else 0x400
        lines.append(("PERIPH", base, size, name))
        for irq in list(p.iter("interrupt")) + list(src.iter("interrupt")):
            irqs[num(irq.findtext("value"))] = irq.findtext("name")
        regs = src.find("registers")
        if regs is None:
            continue
        for r in regs.iter("register"):
            off = num(r.findtext("addressOffset"))
            bits = num(r.findtext("size", str(default_bits)))
            lines.append(("REG", base + off, bits, f"{name}_{r.findtext('name')}"))

    lines += [("IRQ", n, 0, irqs[n]) for n in sorted(irqs)]
    with open(out_path, "w") as f:
        for kind, a, b, n in lines:
            f.write(f"{kind}\t{a:#x}\t{b:#x}\t{n}\n")
    print(f"{len(periphs)} peripherals, {sum(1 for l in lines if l[0] == 'REG')} registers, "
          f"{len(irqs)} IRQs -> {out_path}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
