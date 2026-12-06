#!/usr/bin/env python3
"""The publication guard: what must never be in this public repository, checked on the files git tracks.

    python tools/publish_guard.py        prints `publication guard: N files, clean`, or each finding (exit 1)

Standard library and git only. The CI runs it on every push and pull request; run it yourself before a push
(files you have added count too). It fails on:
  - a tracked file that .gitignore keeps out (OWON's update files, extracted images, decompiles, build output);
  - an update file (*.upp) in any folder;
  - a raw Cortex-M flash image: a file that begins with a vector table (a stack top in RAM, an odd reset
    address in flash), as an application read out of a chip or out of an update file does;
  - a file over 5 MB, or over 20 MB in release/ (the patcher page there holds a patch for every model);
  - the names a decompiler gives (Ghidra: uVar, iVar, puVar ... with a number, local_ with a hex offset,
    param_ with a number, extraout_ / unaff_ with a register) in a text file: decompiled code was copied in.
    The few that the notes quote on purpose are counted in ALLOWED; one more there fails as well;
  - an e-mail address in a text file (placeholder domains such as example.com are allowed).
It cannot see everything: read what you publish as well.
"""
import os
import re
import struct
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MB = 1 << 20
LIMIT = 5 * MB
LIMITS = {"release/": 20 * MB}                     # folder prefix: its own limit
DECOMPILER = re.compile(r"\b(?:[a-z]{1,4}Var\d+|local_[0-9a-f]{2,}|param_\d+|extraout_[a-z]\w*|unaff_[a-z]\w*)\b")
ALLOWED = {"analysis/device/scpi.md": 2}           # quoted on purpose: a crash explained by the stock code's index
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
EMAIL_OK = re.compile(r"@(?:example\.(?:com|org|net)|users\.noreply\.github\.com)$|^git@github\.com$", re.I)


def git(*args):
    return subprocess.run(["git", "-C", ROOT, *args], capture_output=True, check=True).stdout.decode("utf-8", "replace")


def vector_table(head):
    """The first 8 bytes of a Cortex-M application: the stack top (in RAM) and the reset address (Thumb: odd, in flash)."""
    if len(head) < 8:
        return False
    sp, reset = struct.unpack("<II", head[:8])
    return 0x20000000 <= sp <= 0x20100000 and 0x08000000 <= reset < 0x08200000 and reset & 1


def main():
    found = []
    for path in filter(None, git("ls-files", "-z", "--cached", "--ignored", "--exclude-standard").split("\0")):
        found.append(f"{path}: tracked, but .gitignore keeps it out")
    files = [p for p in git("ls-files", "-z").split("\0") if p]
    checked = 0
    for path in files:
        full = os.path.join(ROOT, path)
        if not os.path.isfile(full) or os.path.islink(full):
            continue                                # deleted in the work tree, or a link
        checked += 1
        size = os.path.getsize(full)
        if path.lower().endswith(".upp"):
            found.append(f"{path}: an update file")
        limit = next((n for prefix, n in LIMITS.items() if path.startswith(prefix)), LIMIT)
        if size > limit:
            found.append(f"{path}: {size / MB:.1f} MB, more than the {limit // MB} MB allowed here")
        with open(full, "rb") as f:
            data = f.read()
        if size >= 4096 and vector_table(data):
            found.append(f"{path}: begins with a Cortex-M vector table (a flash image?)")
        if b"\0" in data[:8192]:
            continue                                # binary: no text checks
        text = data.decode("utf-8", "replace")
        hits = [(text.count("\n", 0, m.start()) + 1, m.group()) for m in DECOMPILER.finditer(text)]
        if len(hits) > ALLOWED.get(path, 0):
            shown = ", ".join(f"line {n}: {word}" for n, word in hits[:5]) + (" ..." if len(hits) > 5 else "")
            found.append(f"{path}: {len(hits)} decompiler names ({shown})")
        for m in EMAIL.finditer(text):
            if not EMAIL_OK.search(m.group()):
                found.append(f"{path}: line {text.count(chr(10), 0, m.start()) + 1}: an e-mail address")
    for line in found:
        print("FOUND  " + line)
    print(f"publication guard: {checked} files, " + ("clean" if not found else f"{len(found)} findings"))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
