"""Thermocouple tables for the meter's sensors (fw/sensor.c): writes fw/tc_tables.h.

    python tools/tc_tables.py            write fw/tc_tables.h
    python tools/tc_tables.py --check    only check, write nothing (exit 1 if the tables are not good enough)
    python tools/tc_tables.py --emf K 100    the reference EMF in uV of a type at a temperature (for the tests)

The reference is NIST's ITS-90 function E(t) of each type (tools/data/its90_tc.json). Each table runs from -200 C
to its top in blocks of BLOCK_C degrees; each block has its own step, the largest of STEPS that keeps every 0.1 C
of it within MAX_ERR_C of the reference. The firmware draws straight lines between the points, with whole uV at
the points: the EMF of t, rounded to a whole uV as the meter shows it, is turned back into a temperature exactly
as fw/sensor.c does (integer arithmetic) and compared with t. In the block 0 .. 50 C the cold junction's EMF, read
from the same table, must also be within MAX_CJ_C. Nothing here runs on the scope.
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(HERE, "data", "its90_tc.json")
OUT = os.path.join(ROOT, "fw", "tc_tables.h")

TYPES = "KJTEN"                                   # the order of TC_K .. TC_N in fw/sensor.h
LO = -200
TOP = {"K": 1350, "J": 1200, "T": 400, "E": 1000, "N": 1300}   # K: 1350 (NIST's goes to 1372): whole blocks
BLOCK_C = 50
STEPS = (50, 25, 10, 5)                           # each divides BLOCK_C
MAX_ERR_C = 0.1
MAX_CJ_C = 0.05                                   # the cold junction (0 .. 50 C), read from the same table
MAX_BYTES = 850


def reference(tc):
    ranges = json.load(open(DATA, encoding="utf-8"))["types"][tc]

    def emf_uv(t):
        for r in ranges:
            if r["lo"] <= t <= r["hi"]:
                e = sum(c * t ** k for k, c in enumerate(r["c"]))
                if "exp" in r:
                    a0, a1, a2 = r["exp"]
                    e += a0 * math.exp(a1 * (t - a2) ** 2)
                return e * 1000.0
        raise ValueError(f"type {tc}: {t} C is outside the reference function")
    return emf_uv


def to_mc(ts, es, e):
    """fw/sensor.c's inverse: uV -> m C, or None outside the points."""
    for i in range(len(ts) - 1):
        if es[i] <= e <= es[i + 1]:
            d, step = es[i + 1] - es[i], ts[i + 1] - ts[i]
            return ts[i] * 1000 + ((e - es[i]) * step * 1000 + d // 2) // d
    return None


def to_uv(ts, es, mc):
    """fw/sensor.c's forward function (the cold junction): m C -> uV, to the nearest."""
    for i in range(len(ts) - 1):
        if ts[i] * 1000 <= mc <= ts[i + 1] * 1000:
            d, span = es[i + 1] - es[i], (ts[i + 1] - ts[i]) * 1000
            return es[i] + (d * (mc - ts[i] * 1000) + span // 2) // span
    return None


def worst(ref, ts, es, lo, hi):
    w = 0.0
    for k in range(lo * 10, hi * 10 + 1):
        t = k / 10.0
        mc = to_mc(ts, es, round(ref(t)))
        if mc is None:
            return float("inf")
        w = max(w, abs(mc / 1000.0 - t))
    return w


def cold_junction(ref, ts, es):
    slope = (ref(1.0) - ref(-1.0)) / 2.0          # uV per C near 0 C
    return max(abs(to_uv(ts, es, c * 1000) - ref(c)) / slope for c in range(0, 51))


def choose(tc):
    """Per block the largest step that is good enough: the steps, the points and their EMF in whole uV."""
    ref, steps = reference(tc), []
    for lo in range(LO, TOP[tc], BLOCK_C):
        for step in STEPS:
            ts = list(range(lo, lo + BLOCK_C + 1, step))
            es = [round(ref(t)) for t in ts]
            if worst(ref, ts, es, lo, lo + BLOCK_C) <= MAX_ERR_C and (lo != 0 or cold_junction(ref, ts, es) <= MAX_CJ_C):
                steps.append(step)
                break
        else:
            sys.exit(f"type {tc}: no step is good enough from {lo} C")
    ts, t = [LO], LO
    for step in steps:
        ts += list(range(t + step, t + BLOCK_C + 1, step))
        t += BLOCK_C
    return steps, ts, [round(ref(t)) for t in ts]


def main():
    if sys.argv[1:2] == ["--emf"]:
        print(round(reference(sys.argv[2])(float(sys.argv[3]))))
        return
    lines, total, rows = [], 0, []
    for tc in TYPES:
        ref = reference(tc)
        steps, ts, es = choose(tc)
        d = [es[i + 1] - es[i] for i in range(len(es) - 1)]
        assert all(0 < v < 65536 for v in d), tc
        err, cj = worst(ref, ts, es, LO, TOP[tc]), cold_junction(ref, ts, es)
        assert err <= MAX_ERR_C and cj <= MAX_CJ_C, (tc, err, cj)
        total += 2 * len(d) + len(steps) + 12
        print(f"type {tc}: {LO}..{TOP[tc]} C, {len(steps)} blocks, {len(ts)} points, worst {err:.3f} C, "
              f"cold junction {cj:.3f} C, steps {''.join('5TQF'[STEPS[::-1].index(s)] for s in steps)}")
        lines.append(f"static const uint8_t TC_S_{tc}[{len(steps)}] = {{{', '.join(str(s) for s in steps)}}};")
        lines.append(f"static const uint16_t TC_D_{tc}[{len(d)}] = {{")
        for k in range(0, len(d), 16):
            lines.append("    " + ", ".join(str(v) for v in d[k:k + 16]) + ",")
        lines.append("};")
        rows.append(f"    {{{LO}, {len(steps)}, {es[0]}, TC_S_{tc}, TC_D_{tc}}},   /* {tc}: up to {TOP[tc]} C */")
    print(f"{total} bytes")
    if total > MAX_BYTES:
        sys.exit(f"the tables take {total} bytes, more than {MAX_BYTES}")
    if "--check" in sys.argv[1:]:
        return
    head = [
        "/* Generated by tools/tc_tables.py from tools/data/its90_tc.json (NIST ITS-90 reference functions E(t)).",
        " * Do not edit: run `python tools/tc_tables.py` again. Per type: from lo (C), blocks of " + str(BLOCK_C) + " C, each",
        " * with its step s[b] (C); e0 = the EMF at lo in uV, d[k] = the rise from point k to point k + 1. Straight",
        f" * lines between the points are within {MAX_ERR_C} C of the reference at every 0.1 C, the cold junction's",
        f" * EMF (0 .. 50 C) within {MAX_CJ_C} C. {total} bytes. */",
        "#ifndef TC_TABLES_H",
        "#define TC_TABLES_H",
        "#include <stdint.h>",
        "",
        f"#define TC_BLOCK {BLOCK_C}",
        "",
        "struct tc_table {",
        "    int16_t lo;",
        "    uint8_t blocks;",
        "    int32_t e0;",
        "    const uint8_t *s;",
        "    const uint16_t *d;",
        "};",
        "",
    ]
    tail = ["", "static const struct tc_table TC_TAB[5] = {"] + rows + ["};", "", "#endif", ""]
    open(OUT, "w", encoding="utf-8", newline="\n").write("\n".join(head + lines + tail))
    print("wrote", OUT)


if __name__ == "__main__":
    main()
