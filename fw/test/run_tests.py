#!/usr/bin/env python3
"""Compile and run the firmware's host tests (the patch's C code against a fake of the stock firmware, on the PC).

    python fw/test/run_tests.py

Needs a C compiler for the PC named gcc (or the one the CC variable names). No scope, no OWON file.
CFLAGS_EXTRA adds compiler flags to every compile, for example the sanitizers of the CI's second run (Linux):

    CFLAGS_EXTRA="-fsanitize=address,undefined -fno-sanitize-recover=all -g" python fw/test/run_tests.py

Tests that replay recordings of a real bus say `skipped: ... missing` for each one that is not in fw/test/data:
those recordings are not published. test_decoder.c runs on such recordings only (test_decoder auto data/*.bin)
and is not run here.
"""
import glob
import os
import shlex
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CC = os.environ.get("CC", "gcc")
EXE = ".exe" if os.name == "nt" else ""
BASE = [CC, "-O2", "-Wall", "-Wno-unused-function", "-I.."] + shlex.split(os.environ.get("CFLAGS_EXTRA", ""))
TESTS = [  # name, further sources, arguments, the line that means it passed
    ("test_ui", ["../decoder.c", "../packets.c", "../proto.c", "-lm"], [], "all passed"),
    ("test_menu", [], [], "all passed"),
    ("test_analyze", ["../decoder.c", "../packets.c", "../proto.c", "-lm"], [], "all passed"),
    ("test_lowrate", ["../decoder.c"], [], "all passed"),
    ("test_keepset", [], [], "all passed"),
    ("test_proto", ["../proto.c", "../decoder.c", "../packets.c"], ["can", "data/synth_can.bin", "1000000", "8"],   # the harness the app's tests build
     "CRC OK ACK : 18 DA F1 10 03 02 10 03"),
]


def main():
    bad = 0
    for name, more, args, want in TESTS:
        exe = os.path.join(HERE, name + EXE)
        if os.path.exists(exe):
            os.remove(exe)                                   # never the result of an old binary
        c = subprocess.run(BASE + ["-o", name, name + ".c"] + more, cwd=HERE, capture_output=True, text=True, errors="replace")
        if c.returncode or not os.path.exists(exe):
            bad += 1
            print(f"FAILED  {name}: does not compile\n{c.stdout}{c.stderr}")
            continue
        r = subprocess.run([exe] + args, cwd=HERE, capture_output=True, text=True, errors="replace")
        lines = (r.stdout + r.stderr).strip().splitlines()
        last = lines[-1] if lines else "(no output)"
        ok = want in last
        bad += not ok
        print(f"{'ok      ' if ok else 'FAILED  '}{name}: {last}" + ("  (the known baseline)" if ok and "FAILURES" in want else ""))
    print("all host tests as expected" if not bad else f"{bad} NOT as expected")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
