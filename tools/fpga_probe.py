#!/usr/bin/env python3
"""Run a list of FPGA write-tracer experiments (fw/trace.c) and record which registers change.

  fpga_probe.py experiments.txt [out.txt]

Each non-comment line: `name | action | undo` where action/undo are `;`-separated steps:
  :SCPI COMMAND       sent over USB          k<n>   :PRACTISE:KEYSET n
  w<seconds>          wait                   (default wait after the action: 1.5 s)
Tracing is switched on at the start and off (shadow cleared) at the end, so the file buffer is
clean again. Never put file operations (Save ...) in an experiment.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from fpga_trace import clear, diff, read_shadow  # noqa: E402
from scope_usb import Scope  # noqa: E402


def run(scope, steps):
    for st in [x.strip() for x in steps.split(";") if x.strip()]:
        if st[0] == "w":
            time.sleep(float(st[1:]))
        elif st[0] == "k":
            scope.send(f":PRACTISE:KEYSET {int(st[1:], 0)}")
            time.sleep(0.6)
        else:
            scope.send(st)
            time.sleep(0.4)


def main():
    lines = [l.split("|") for l in open(sys.argv[1]) if l.strip() and not l.startswith("#")]
    out = open(sys.argv[2], "a") if len(sys.argv) > 2 else None
    scope = Scope()
    clear(True)
    try:
        for parts in lines:
            name, action = parts[0].strip(), parts[1]
            undo = parts[2] if len(parts) > 2 else ""
            before = read_shadow()
            run(scope, action)
            time.sleep(1.5)
            rows, quiet = diff(before, read_shadow())
            text = f"{name}  [{action.strip()}]: {len(rows)} registers changed\n" + "\n".join(rows) + \
                   "\n  rewritten, same value: " + (" ".join(quiet) or "-") + "\n"
            if undo.strip():
                run(scope, undo)
                time.sleep(1.0)
            print(text, flush=True)
            if out:
                out.write(text + "\n")
                out.flush()
    finally:
        clear(False)


if __name__ == "__main__":
    main()
