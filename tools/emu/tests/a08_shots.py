#!/usr/bin/env python3
"""OWON's stock V4.10.0 program ("A08", an HDS2102S_LS file) beside the stock V2.5.1 program ("A05"), both as an
HDS2102S, in the emulator (PC only; not a unittest; stock programs only, nothing is patched).

    python tools/emu/tests/a08_shots.py [--a08 owon_firmwares/Scope.upp] [--a05 extracted/mcu_app.bin]
                                        [--out analysis/emu_a08] [--lang 1] [--no-cache]

Both programs boot with the factory block saying HDS2102S_LS / HDS2102S (Machine(model=...)) and walk the same
keys as model_shots.py: Trigger, CH, Hori, Measure, Save, System + down, Mode x3. A08's factory block also gets
the version text of its package, as the bootloader writes it at an install (Machine(version=...)); A05 keeps the
"V2.5.1" of the flash backup. Both get the serial number 00000000 (Machine(serial=...)), so that neither the
*IDN? replies nor the About box show this unit's. The first picture is the screen as booted (first start, empty drive: language 0,
Chinese). Then the language byte of the settings (+8) is set to --lang (1 = English; -1 leaves it) by writing
the emulated RAM, so that the menus can be read.

Writes <out>/NN_<step>.png: A05 on the left, A08 on the right, and under them where the two UI layers differ
(white = differs); and <out>/emulator.log. Prints for each program: booted or not, *IDN? (serial number masked),
any firmware fault, the FPGA registers outside the model; and per step how many pixels differ.
The emulated hardware is the HDS2202S's for both (tools/emu/README.md).
"""
import argparse
import os
import re
import sys
import traceback

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
sys.path.insert(0, ROOT)

from PIL import Image, ImageDraw                              # noqa: E402
from tools.emu import Machine, FirmwareFault, load_image      # noqa: E402

MODEL = ("HDS2102S_LS", "HDS2102S")
# (label, keys before the shot, keys after it); key numbers as tools/emu/README.md
STEPS = [("Trigger", [17], [8]), ("CH", [6], [8]), ("Hori", [7], [8]), ("Measure", [15], [8]),
         ("Save", [10], [8]),
         ("System", [9], []), ("System, further down", [12] * 9, [8]),
         ("Mode 1 (multimeter)", [5], []), ("Mode 2 (generator)", [5], []), ("Mode 3 (back to the scope)", [5], []),
         # beyond model_shots.py: the one screen found that differs (version text, checksum)
         ("System, System, 2 of 2, About", [9, 2, 4, 1], [8, 8])]
SERIAL = "00000000"                     # in the factory block for these runs: nothing here shows the unit's own
MODE_NAMES = {0: "oscilloscope", 1: "generator", 2: "multimeter"}


def mask(idn):
    """The *IDN? reply without the serial number (its third field)."""
    parts = idn.split(",")
    if len(parts) >= 3:
        parts[2] = "<serial>"
    return ",".join(parts)


def run(path, lang, cache, log):
    """-> dict: program, booted, idn, fault, shots [(label, Picture)], modes, unknown FPGA registers"""
    r = {"program": "?", "booted": False, "idn": None, "fault": None, "shots": [], "modes": [], "unknown": [],
         "notes": []}
    try:
        image = load_image(path)
        r["program"] = f"{image.target.name} ({image.target.version})"
        m = Machine(image, model=MODEL, version=image.package_version, serial=SERIAL, cache=cache, log=log)
        r["booted"] = m.booted
        r["idn"] = mask(m.scpi("*IDN?").strip())
        r["shots"].append(("start, as booted", m.screenshot()))
        if lang >= 0:
            m.wr(m.t.SETTINGS + 8, bytes([lang]))
        for label, keys, after in STEPS:
            for k in keys:
                m.key(k, settle_ms=250)
            m.wait_ms(400)
            r["shots"].append((label, m.screenshot()))
            if label.startswith("Mode"):
                r["modes"].append(MODE_NAMES.get(m.mode, str(m.mode)))
            for k in after:
                m.key(k, settle_ms=250)
        r["unknown"] = sorted(m.fpga.unknown)
        r["notes"] = list(m.notes)
    except FirmwareFault as e:
        r["fault"] = e.report
    except Exception as e:                           # noqa: BLE001 (reported, not hidden)
        r["fault"] = "emulator error: " + "".join(traceback.format_exception_only(type(e), e)).strip()
    return r


def pair(label, a, b, names):
    """A05 | A08 at twice the size, and the pixels of the UI layer that differ."""
    w, h = 640, 480
    img = Image.new("RGB", (2 * w + 30, h + 240 + 70), "white")
    d = ImageDraw.Draw(img)
    d.text((10, 6), label, fill="black")
    for j, (pic, name) in enumerate(zip((a, b), names)):
        d.text((10 + j * (w + 10), 22), name, fill="black")
        if pic is not None:
            img.paste(pic.image().convert("RGB").resize((w, h)), (10 + j * (w + 10), 38))
    n = None
    if a is not None and b is not None:
        ia, ib = a.indices, b.indices
        diff = bytes(255 if x != y else 0 for x, y in zip(ia, ib))
        n = sum(1 for v in diff if v)
        d.text((10, h + 46), f"UI layer, colour index per pixel: {n} of 76800 pixels differ (white below)", fill="black")
        img.paste(Image.frombytes("L", (320, 240), diff).convert("RGB"), (10, h + 62))
    return img, n


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--a08", default=os.path.join(ROOT, "owon_firmwares", "Scope.upp"))
    ap.add_argument("--a05", default=os.path.join(ROOT, "extracted", "mcu_app.bin"))
    ap.add_argument("--out", default=os.path.join(ROOT, "analysis", "emu_a08"))
    ap.add_argument("--lang", type=int, default=1, help="language byte for the walk (0 Chinese, 1 English; -1: as booted)")
    ap.add_argument("--no-cache", action="store_true")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    results = []
    with open(os.path.join(a.out, "emulator.log"), "w", encoding="utf-8") as log:
        for path in (a.a05, a.a08):
            log.write(f"==== {os.path.relpath(path, ROOT)}\n")
            r = run(path, a.lang, not a.no_cache, log)
            results.append(r)
            print(f"{r['program']}: {'booted' if r['booted'] else 'did NOT boot'}; *IDN? -> {r['idn']!r}; "
                  f"fault: {'none' if r['fault'] is None else ''}", flush=True)
            if r["fault"]:
                print(r["fault"], flush=True)
            print(f"   Mode key x3 -> {', '.join(r['modes']) or '-'}; FPGA registers outside the model: "
                  f"{[('read ' if k == 'r' else 'written ') + hex(reg) for k, reg in r['unknown']] or 'none'}; "
                  f"emulator notes: {r['notes'] or 'none'}", flush=True)
    ra, rb = results
    names = [f"{r['program']}   *IDN? {r['idn']}" for r in results]
    labels = [l for l, _ in (ra["shots"] if len(ra["shots"]) >= len(rb["shots"]) else rb["shots"])]
    da, db = dict(ra["shots"]), dict(rb["shots"])
    for i, label in enumerate(labels):
        img, n = pair(label, da.get(label), db.get(label), names)
        name = f"{i:02d}_{re.sub(r'[^a-z0-9]+', '_', label.lower()).strip('_')}.png"
        img.save(os.path.join(a.out, name))
        print(f"   {name:40} {'one program has no picture' if n is None else f'{n} pixels differ'}", flush=True)
    return 1 if any(r["fault"] for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
