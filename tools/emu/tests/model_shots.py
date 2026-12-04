#!/usr/bin/env python3
"""The stock firmware and our patch as other models of the family, in the emulator (PC only; not a unittest).

    python tools/emu/tests/model_shots.py [--package fw/build/usb/Scope.upp] [--out analysis/firmware_compare/models]
                                          [--only HDS3202S,HDS2202]

All of OWON's current HDS200 / HDS300 firmware carries the same program as the HDS2202S V2.5.1; the model is
read at run time from the factory block (analysis/firmware_compare/README.md). Here the emulator's factory block
gets each model's name (Machine(model=...)), and both the stock program and our patched one walk through the
same keys: every menu, the multimeter, the generator, and for the patch a decode with its Details list.

Writes <out>/<model>.png: one row per step, stock on the left, ours on the right; and prints for each model
and program whether it booted, *IDN?, and any firmware fault. The emulated hardware stays this unit's (an
HDS2202S_LS board): what differs per model is only what the program decides from the name.
"""
import argparse
import os
import sys
import traceback

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PIL import Image, ImageDraw                 # noqa: E402
from tools.emu import Machine, FirmwareFault     # noqa: E402
from lane_shots import CAPTURES, Record          # noqa: E402

MODELS = [("HDS2202S_LS", "HDS2202S"), ("HDS2202SE_LS", "HDS3202S"), ("HDS2202_LS", "HDS2202"),
          ("HDS2102S_LS", "HDS2102S"), ("HDS2102SE_LS", "HDS310S"), ("HDS2102_LS", "HDS2102"),
          ("HDS242S_1", "HDS242S"), ("HDS272SE_1", "HDS307S"), ("HDS272_1", "HDS272")]
# (label, keys before the shot, keys after it); key numbers as tools/emu/README.md
STEPS = [("start", [], []),
         ("Trigger", [17], [8]), ("CH", [6], [8]), ("Hori", [7], [8]), ("Measure", [15], [8]),
         ("Save", [10], [8]),
         ("System", [9], []), ("System, further down", [12] * 9, [8]),
         ("Mode: multimeter", [5], []), ("Mode: next (generator?)", [5], []), ("Mode: back to the scope", [5], [])]


def walk(m, decode):
    shots = []
    for label, keys, after in STEPS:
        for k in keys:
            m.key(k, settle_ms=250)
        m.wait_ms(400)
        shots.append((label, m.screenshot()))
        for k in after:
            m.key(k, settle_ms=250)
    while m.scpi(":MODe?").strip().upper() not in ("SCOPE", "OSC", "") and len(shots) < 20:
        m.key(5, settle_ms=300)
        break
    if decode:
        m.scpi(":ACQuire:DEPMem 8K")
        m.scpi(":HORizontal:SCALe 500us")
        m.wait_ms(600)
        m.key(18, settle_ms=400)
        for k in (10, 14):
            m.key(k, settle_ms=200)
        m.fpga.sample = Record(m.fpga, open(os.path.join(CAPTURES, "gen_dmx_inverted_1M_0.bin"), "rb").read())
        m.scpi(":DECode RUN", settle_ms=500)
        m.wait_ms(400)
        shots.append(("decode: the line", m.screenshot()))
        m.key(2, settle_ms=300)
        shots.append(("decode: Details", m.screenshot()))
        m.key(8, settle_ms=300)
        m.fpga.sample = 0
    return shots


def run(package, model, decode, log):
    try:
        m = Machine(package, model=model, log=log)
        idn = m.scpi("*IDN?").strip()
        return idn, walk(m, decode), None
    except FirmwareFault as e:
        return None, [], f"firmware fault: {e}"
    except Exception as e:                           # noqa: BLE001 (reported, not hidden)
        return None, [], "".join(traceback.format_exception_only(type(e), e)).strip()


def sheet(rows, title):
    w, h = 320 * 2, 240 * 2
    img = Image.new("RGB", (2 * w + 30, 40 + len(rows) * (h + 26)), "white")
    d = ImageDraw.Draw(img)
    d.text((10, 10), title, fill="black")
    d.text((10, 26), "stock program (left)  /  our patch (right)", fill="black")
    for i, (label, a, b) in enumerate(rows):
        y = 40 + i * (h + 26)
        d.text((10, y + 4), label, fill="black")
        for j, pic in enumerate((a, b)):
            if pic is not None:
                img.paste(pic.image().convert("RGB").resize((w, h)), (10 + j * (w + 10), y + 20))
    return img


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", default=os.path.join(ROOT, "fw", "build", "usb", "Scope.upp"))
    ap.add_argument("--stock", default=os.path.join(ROOT, "extracted", "mcu_app.bin"))
    ap.add_argument("--out", default=os.path.join(ROOT, "analysis", "firmware_compare", "models"))
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    log = open(os.path.join(a.out, "emulator.log"), "w", encoding="utf-8")
    for model in MODELS:
        if only and model[1] not in only:
            continue
        s_idn, s_shots, s_err = run(a.stock, model, False, log)
        p_idn, p_shots, p_err = run(a.package, model, True, log)
        print(f"{model[1]:9} ({model[0]}): stock {s_idn or s_err} | patched {p_idn or p_err}", flush=True)
        labels = [l for l, _ in p_shots] or [l for l, _ in s_shots]
        sd, pd = dict(s_shots), dict(p_shots)
        rows = [(l, sd.get(l), pd.get(l)) for l in labels]
        if rows:
            sheet(rows, f"{model[1]} (internal model {model[0]})").save(os.path.join(a.out, f"{model[1]}.png"))


if __name__ == "__main__":
    main()
