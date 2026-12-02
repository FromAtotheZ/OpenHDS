#!/usr/bin/env python3
"""Expected events for fw/test/test_lowrate.c: the Python reference decoders (desktop/scopedecode:
peak_levels, released_mask, amp2_decode, mid1_decode - the tested port of experiments/low_rate/lowrate.py)
run on the capture files, as text.

    desktop/.venv/Scripts/python.exe experiments/quick/ws/fw/test/gen_lowrate.py     (needs numpy)
    -> experiments/quick/ws/fw/test/data/lowrate_expected.txt

Cases: the generator captures at 500 kSa/s (amp2) and 250 kSa/s (mid1), whole and without their last
32 samples (the write-up's count: 1240 and 3583 bytes); the generator and bus captures at 1 MSa/s
and the 1 MSa/s captures of fw/test/data with every 2nd sample (amp2, 2 phases) and every 4th
(mid1, 4 phases).
One block per case:
    case <file> <step> <phase> <cut> <inverted> <samples per bit> <low> <high> <released | x> <mark threshold> <events> <cut_at | -1>
    <B|X|K|M> <value> <start sample> <1 = flagged uncertain>
`case ... none` = the reference finds no two levels. The event's end is not written (the firmware
keeps the start).
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", "..", "..", ".."))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(ROOT, "desktop"))

from scopedecode import core, decoders, levels          # noqa: E402

DEVICE = os.path.join(ROOT, "experiments", "low_rate", "device")
DATA = os.path.join(HERE, "data")
out = []
counts = {}


def case(folder, name, step, phase, cut, inverted, spb):
    raw = np.frombuffer(open(os.path.join(folder, name), "rb").read(), dtype=np.int8)
    if cut:
        raw = raw[:-cut]
    x = core.as_codes(raw, inverted)[phase::step]
    lv = levels.peak_levels(x)
    head = f"case {name} {step} {phase} {cut} {int(inverted)} {spb}"
    if lv is None:
        out.append(head + " none")
        return
    ev, cut_at = (decoders.amp2_decode if spb == 2 else decoders.mid1_decode)(x, lv)
    out.append(f"{head} {lv.low} {lv.high} {'x' if lv.released is None else lv.released} {lv.mark_threshold} {len(ev)} "
               f"{-1 if cut_at is None else cut_at}")
    for e in ev:
        out.append(f"{e.kind} {e.value} {e.start} {int('W' in e.flags)}")
    key = (name.rsplit("_", 1)[0] if name.startswith("gen") else "other", step, cut, spb)
    counts[key] = counts.get(key, 0) + sum(1 for e in ev if e.kind == "B")


for k in range(6):
    for cut in (0, 32):
        case(DEVICE, f"gen_dmx_inverted_500k_{k}.bin", 1, 0, cut, True, 2)
        case(DEVICE, f"gen_dmx_inverted_250k_{k}.bin", 1, 0, cut, True, 1)
thin = [(DEVICE, f"gen_dmx_inverted_1M_{k}.bin", True) for k in range(6)]
thin += [(DEVICE, f"bus_rdm_1M_{k}.bin", False) for k in range(1, 9)]
thin += [(DATA, n, False) for n in sorted(os.listdir(DATA)) if n.startswith("hunt_8k_") or n in ("meas_ch1.bin", "fft_ch1.bin", "usb_mem.bin")]
for folder, name, inverted in thin:
    for phase in range(2):
        case(folder, name, 2, phase, 0, inverted, 2)
    for phase in range(4):
        case(folder, name, 4, phase, 0, inverted, 1)
open(os.path.join(DATA, "lowrate_expected.txt"), "w", newline="\n").write("\n".join(out) + "\n")
print(f"{sum(1 for l in out if l.startswith('case'))} cases, {len(out)} lines")
for key in sorted(counts):
    print(key, counts[key])
