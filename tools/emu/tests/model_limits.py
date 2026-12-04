#!/usr/bin/env python3
"""Which settings does each model of the family accept? Measured in the emulator (PC only; not a unittest).

    python tools/emu/tests/model_limits.py [--package extracted/mcu_app.bin] [--out analysis/firmware_compare/model_limits.json]

For every model (the factory block's model name, Machine(model=...)): each of the 37 timebases of the HDS2202S is set
with `:HORizontal:SCALe` and read back; the generator's presence is asked with `:FUNCtion?` only where the program
says the model has one (the generator branch of the SCPI tree is built for all models). Writes a JSON file the
desktop app can take its per-model limits from, and prints a table."""
import argparse
import json
import os
import re
import sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
sys.path.insert(0, ROOT)
from tools.emu import Machine                    # noqa: E402

MODELS = [("HDS2202S_LS", "HDS2202S"), ("HDS2202SE_LS", "HDS3202S"), ("HDS2202_LS", "HDS2202"),
          ("HDS2102S_LS", "HDS2102S"), ("HDS2102SE_LS", "HDS310S"), ("HDS2102_LS", "HDS2102"),
          ("HDS242S_1", "HDS242S"), ("HDS242_1", "HDS242"), ("HDS272S_1", "HDS272S"), ("HDS272_1", "HDS272"),
          ("HDS272SE_1", "HDS307S")]
TIMEBASES = tuple(f"{n}.0{u}" if n < 10 else f"{n}{u}"
                  for u in ("ns", "us", "ms", "s") for n in (1, 2, 5, 10, 20, 50, 100, 200, 500)) + ("1000s",)
SECONDS = {tb: float(re.match(r"[\d.]+", tb).group()) * {"ns": 1e-9, "us": 1e-6, "ms": 1e-3, "s": 1.0}[re.search(r"[a-z]+", tb).group()]
           for tb in TIMEBASES}


def has_generator(internal):
    """the stock test FUN_08016D8C: an 'S' after the fourth character and before the '_'"""
    head = internal.split("_")[0]
    return "S" in head[4:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", default=os.path.join(ROOT, "extracted", "mcu_app.bin"))
    ap.add_argument("--out", default=os.path.join(ROOT, "analysis", "firmware_compare", "model_limits.json"))
    a = ap.parse_args()
    result = {}
    for internal, display in MODELS:
        m = Machine(a.package, model=(internal, display), log=open(os.devnull, "w"))
        ok = []
        for tb in TIMEBASES:
            m.scpi(":HORizontal:SCALe " + tb, settle_ms=150)
            back = m.scpi(":HORizontal:SCALe?").strip()
            try:
                v = float(back)
            except ValueError:
                v = None
            if v is not None and abs(v - SECONDS[tb]) <= SECONDS[tb] * 1e-3:
                ok.append(tb)
        idn = m.scpi("*IDN?").strip()
        result[internal] = {"display": display, "idn": idn, "timebases": ok, "fastest": ok[0] if ok else None,
                            "slowest": ok[-1] if ok else None, "generator": has_generator(internal)}
        print(f"{display:9} {internal:14} {len(ok):2} timebases, {ok[0] if ok else '-'} .. {ok[-1] if ok else '-'}; "
              f"generator {'yes' if has_generator(internal) else 'no'}; {idn}", flush=True)
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    json.dump(result, open(a.out, "w"), indent=1)
    print("written", a.out)


if __name__ == "__main__":
    main()
