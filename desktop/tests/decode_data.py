"""Shared by the scopedecode tests: the captures of experiments/low_rate, the experiment's own code
(lowrate.py, the reference the port is compared with) and a builder for made-up UART signals.

Nothing here talks to the scope and nothing is written under experiments/: lowrate.py is imported
with byte-code writing switched off.

Captures used (raw signed 8-bit samples, one byte per sample, 8000 samples each):
  gen_dmx_inverted_{1M,500k,250k}_{0..5}   the scope's generator playing a DMX frame of 180 slots,
                                           slot k = k, electrically inverted
  bus_rdm_1M_{1..8}                        real RDM traffic at 1 MSa/s, with the scope's own decode
                                           of the same capture in the .txt beside it
The other files of that folder are not read (noise, or unknown vertical settings).
"""
import os
import sys

import numpy as np

import helpers

LOW_RATE = os.path.join(helpers.PROJECT, "experiments", "low_rate")
DEVICE = os.path.join(LOW_RATE, "device")
RESULTS = os.path.join(LOW_RATE, "results")

TAIL = 32                      # last samples of a two-channel record that do not continue the signal
RATES = {"1M": 1_000_000, "500k": 500_000, "250k": 250_000}
GEN = {rate: [f"gen_dmx_inverted_{rate}_{k}" for k in range(6)] for rate in RATES}
BUS = [f"bus_rdm_1M_{k}" for k in range(1, 9)]
FRAME = bytes(range(181))      # the generator's frame: start code 0, then slot k = k for k = 1..180

_lowrate = None


def missing():
    """Why the tests that need the experiment cannot run, or None."""
    if not os.path.isfile(os.path.join(LOW_RATE, "lowrate.py")):
        return "experiments/low_rate/lowrate.py not found"
    for name in [n for names in GEN.values() for n in names] + BUS:
        if not os.path.isfile(os.path.join(DEVICE, name + ".bin")):
            return f"experiments/low_rate/device/{name}.bin not found"
    return None


def missing_results():
    """Why the tests that compare with the experiment's stored results cannot run, or None."""
    for name in ("reference.txt", "emulated.csv", "emulated_v1.txt"):
        if not os.path.isfile(os.path.join(RESULTS, name)):
            return f"experiments/low_rate/results/{name} not found"
    return None


def lowrate():
    """experiments/low_rate/lowrate.py as a module; no __pycache__ is left behind in experiments/."""
    global _lowrate
    if _lowrate is None:
        before = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        sys.path.insert(0, LOW_RATE)
        try:
            import lowrate as module
        finally:
            sys.path.remove(LOW_RATE)
            sys.dont_write_bytecode = before
        _lowrate = module
    return _lowrate


def raw(name):
    """The file as it is: int8, 8000 samples."""
    return np.fromfile(os.path.join(DEVICE, name + ".bin"), dtype=np.int8)


def codes(name, cut=0, inverted=False):
    """The samples the way lowrate.py works on them: int64, the last `cut` samples dropped, negated
    for a capture of an inverted line."""
    x = raw(name).astype(np.int64)
    if cut:
        x = x[:len(x) - cut]
    return -x if inverted else x


def scope_report(name):
    """The scope's own decode of a bus capture: the text of the .txt beside it."""
    with open(os.path.join(DEVICE, name + ".txt"), encoding="ascii") as f:
        return f.read()


# ---- made-up signals ----

def uart(items, spb, low=-40, high=30, released=None):
    """Samples of a UART line at a whole number of samples per bit, 8 data bits LSB first, 2 stop bits.

    items: ("mark", bits), ("break", bits), ("released", bits) for a bus nobody drives (level
    `released`), ("byte", value) or ("byte", value, False) for a byte whose stop bits are low."""
    out = []
    for item in items:
        kind = item[0]
        if kind == "mark":
            out += [high] * int(item[1] * spb)
        elif kind == "break":
            out += [low] * int(item[1] * spb)
        elif kind == "released":
            out += [released] * int(item[1] * spb)
        else:
            value, stop_ok = item[1], (item[2] if len(item) > 2 else True)
            bits = [0] + [(value >> k) & 1 for k in range(8)] + ([1, 1] if stop_ok else [0, 0])
            for bit in bits:
                out += [high if bit else low] * spb
    return np.array(out, dtype=np.int8)


def packet(start_code, data=(), brk=25, mab=3):
    """The items of one packet: break, mark after break, start code, data bytes."""
    return [("break", brk), ("mark", mab), ("byte", start_code)] + [("byte", v) for v in data]


def random_signal(rng, spb, n=3000):
    """A noisy made-up line for comparing the port with lowrate.py on paths the captures may not
    take: random bytes, breaks, gaps, a released bus, framing errors, spikes, a drifting sample clock."""
    low, high = int(rng.integers(-110, -20)), int(rng.integers(10, 110))
    released = int(rng.integers(low + 15, high - 15)) if rng.random() < 0.5 and high - low > 60 else None
    items = [("mark", int(rng.integers(0, 30)))]
    while sum(11 if i[0] == "byte" else i[1] for i in items) * spb < n * 1.2:
        roll = rng.random()
        if roll < 0.08:
            items.append(("break", int(rng.integers(12, 60))))
            items.append(("mark", int(rng.integers(1, 8))))
        elif roll < 0.14:
            items.append(("mark", int(rng.integers(1, 40))))
        elif roll < 0.18 and released is not None:
            items.append(("released", int(rng.integers(8, 60))))
            items.append(("mark", int(rng.integers(0, 4))))
        elif roll < 0.21:
            items.append(("byte", int(rng.integers(0, 256)), False))
        else:
            items.append(("byte", int(rng.choice([0, 0xFF, 0x55, 0xCC, int(rng.integers(0, 256))]))))
    fine = uart(items, spb * 4, low, high, released).astype(np.float64)       # 4 fine samples per sample
    step = 4.0 * (1.0 + float(rng.choice([0.0, 0.0, 3e-4, -3e-4, 5e-3, -5e-3])))
    pos = float(rng.integers(0, 4)) + np.arange(n) * step
    x = fine[np.clip(np.floor(pos).astype(np.int64), 0, len(fine) - 1)]
    if rng.random() < 0.5:                                                    # slow edges: mid-level samples
        x = np.convolve(x, [0.25, 0.5, 0.25], "same")
    x = x + rng.normal(0.0, float(rng.choice([0.0, 0.7, 2.0, 6.0])), n)
    spikes = rng.random(n) < float(rng.choice([0.0, 0.002, 0.02]))
    x = np.where(spikes, x + rng.normal(0.0, 50.0, n), x)
    return np.clip(np.rint(x), -128, 127).astype(np.int64)
