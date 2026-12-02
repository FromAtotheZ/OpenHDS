#!/usr/bin/env python3
"""Query analysis/mcu_app_decomp.c.

    python fn.py show 0803d498 [more addrs/names...]   print whole functions
    python fn.py grep "regex"                          list functions whose body matches
    python fn.py callers 0803d498                      functions that call it
"""
import os
import re
import sys

DECOMP = os.path.join(os.path.dirname(__file__), "..", "analysis", "mcu_app_decomp.c")
HDR = re.compile(r"^// ==== (\S+) @ ([0-9a-f]{8}) \((\d+) bytes\)$", re.M)


def load():
    text = open(DECOMP, encoding="utf-8", errors="replace").read()
    heads = list(HDR.finditer(text))
    funcs = []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        funcs.append((m.group(1), m.group(2), int(m.group(3)), text[m.start():end].rstrip()))
    return funcs


def match(f, key):
    key = key.lower().removeprefix("0x")
    return f[1] == key.zfill(8) or f[0].lower() == key


def main():
    cmd, args = sys.argv[1], sys.argv[2:]
    funcs = load()
    if cmd == "show":
        for key in args:
            for f in funcs:
                if match(f, key):
                    print(f[3], "\n")
    elif cmd == "grep":
        rx = re.compile(args[0])
        for name, addr, size, body in funcs:
            hits = [l.strip() for l in body.splitlines()[1:] if rx.search(l)]
            if hits:
                print(f"{addr} {name} ({size}b): {hits[0][:110]}" + (f"  [+{len(hits) - 1}]" if len(hits) > 1 else ""))
    elif cmd == "callers":
        target = [f for f in funcs if match(f, args[0])][0][0]
        rx = re.compile(r"\b" + re.escape(target) + r"\s*\(")
        for name, addr, size, body in funcs:
            if name != target and rx.search(body):
                print(f"{addr} {name} ({size}b)")


if __name__ == "__main__":
    main()
